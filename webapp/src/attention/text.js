// Why a run is where it is, in words: what attention_of (selectors/attention.js) found, for the cards, the run pane,
// the tiles, the rows and the sections' headers. Numbers read like the cards' metrics: same scale, precision and unit.
import { reads_as_percent } from "../utils/compare";
import { attention_kinds } from "../selectors/attention";
import { delta_text, format_metric, signed, tolerance_text } from "../components/metricFormat";
import { metric_info } from "../utils/metricDefinitions";

// "-5%", "-0.3%", or null where a relative change means nothing: from 0 or close to it, for metrics in dB...
export const relative_text = ({ delta_relative }, metric) => {
  if (!reads_as_percent(delta_relative, metric)) return null;
  const percent = 100 * delta_relative;
  if (Math.abs(percent) < 0.05) return percent === 0 ? '0%' : `${percent < 0 ? '-' : '+'}<0.1%`;
  return signed(`${Number(percent.toFixed(Math.abs(percent) < 1 ? 1 : 0)).toLocaleString('en-US')}%`);
};

// Why a run misses its targets: "PSNR 28.1 dB, target ≥ 30 dB", or the reason it gave
export const missed_reason_text = (reason, available_metrics) => {
  if (!('metric' in reason)) return reason.reason;
  const metric = metric_info(available_metrics, reason.metric);
  // nothing is under 0 failures
  const sign = reason.smaller_is_better && reason.target === 0 ? '' : reason.smaller_is_better ? '≤ ' : '≥ ';
  return `${metric.short_label} ${format_metric(reason.value, metric)}, target ${sign}${format_metric(reason.target, metric)}`;
};
const missed_text_of = ({ reasons, change: decided, like_reference, fixed }, available_metrics, reference, shown) => {
  const [first, ...rest] = reasons;
  const change = shown?.has(decided?.key) ? null : decided;
  const metric = change && metric_info(available_metrics, change.key);
  // the first reason names its metric already: "PSNR 28.1 dB, target ≥ 30 dB", then "-1.8 dB"
  const same_metric = change?.key === first.metric;
  return {
    text: missed_reason_text(first, available_metrics),
    more: [
      change && same_metric && delta_text(change.delta, metric),
      ...rest.map(reason => missed_reason_text(reason, available_metrics)),
      like_reference && `misses ${reasons.length > 1 ? 'them' : 'it'} in ${reference} too`,
      fixed && `failed in ${reference}`,
      change && !same_metric && `${metric.short_label} ${delta_text(change.delta, metric)}`,
    ].filter(Boolean).join(' · '),
  };
};

// The others that changed the same way: "also worse: Halo +4 pts, Noise +2 and 3 more". Two are named: it's one line
const max_named = 2;
const others_text = (others, how, available_metrics) => {
  const named = others.slice(0, max_named).map(change => {
    const metric = metric_info(available_metrics, change.key);
    return `${metric.short_label} ${delta_text(change.delta, metric)}`;
  });
  const more = others.length - named.length;
  return `also ${how}: ${named.join(', ')}${more > 0 ? ` and ${more} more` : ''}`;
};

/**
 * { label, text, more, detail }
 * - label: the kind, "Regressed"
 * - text: what decided, in a few words that fit a tile: "PSNR -1.8 dB". '' when the label says it all.
 * - more: what else there is to know, "now misses its target ≥ 30 dB, also worse: Halo +4 pts". '' without any.
 * - detail: `more` after the relative change, "-5%, now misses...", for places that don't show the metrics themselves.
 * `reference`: what the page calls the reference compared.
 * `shown`: a Set of the metrics whose change shows next to it (a card's tags): not said again.
 */
export const attention_text = (attention, available_metrics, reference = 'the reference', shown = undefined) => {
  const { kind, change, missed, like_reference, fixed } = attention;
  const { label: kind_label, run_label } = attention_kinds[kind];
  const label = run_label ?? kind_label;
  if (kind === 'missed') {
    const { text, more } = missed_text_of(attention, available_metrics, reference, shown);
    return { label, text, more, detail: more };
  }
  if (kind === 'failed') return { label, text: like_reference ? `Fails in ${reference} too` : '', more: '', detail: '' };
  if (fixed) return { label: 'Fixed', text: `Failed in ${reference}`, more: '', detail: '' };
  if (!change) return { label, text: '', more: '', detail: '' };
  const metric = metric_info(available_metrics, change.key);
  const is_shown = !!shown?.has(change.key);
  const others = shown ? attention.others.filter(({ key }) => !shown.has(key)) : attention.others;
  // without the change before it, the metric's name
  const target = missed && `${is_shown ? `${metric.short_label} ` : ''}now misses its target ${metric.smaller_is_better ? '≤' : '≥'} ${format_metric(metric.target, metric)}`;
  const how = { regressed: 'worse', improved: 'better' }[kind] ?? 'changed';
  const tolerated = kind === 'small' && change.tolerated && `within the tolerance of ${tolerance_text(metric)}`;
  const more = [target, tolerated, others.length > 0 && others_text(others, how, available_metrics)].filter(Boolean).join(', ');
  return {
    label,
    text: is_shown ? '' : `${metric.short_label} ${delta_text(change.delta, metric)}`,
    more,
    detail: [relative_text(change, metric), more].filter(Boolean).join(', '),
  };
};

// In one sentence, for tooltips and screen readers: "Regressed: PSNR -1.8 dB (-5%)"
export const attention_sentence = (attention, available_metrics, reference) => {
  const { label, text, detail } = attention_text(attention, available_metrics, reference);
  return `${label}${text && `: ${text}`}${detail && ` (${detail})`}`;
};
