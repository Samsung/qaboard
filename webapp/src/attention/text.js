// Why a run is where it is, in words: what attention_of (selectors/attention.js) found, for the cards, the run pane,
// the tiles, the rows and the sections' headers. Numbers read like the cards' metrics: same scale, precision and unit.
import { attention_kinds } from "../selectors/attention";
import { format_metric } from "../components/metrics";
import { metric_info } from "../utils";

const signed = text => text.startsWith('-') ? text : `+${text}`;

// "-1.8 dB". Percentages change by points: "+5% (+80%)" would be two different things.
export const delta_text = (change, metric) => {
  const percentage = metric.suffix?.trim() === '%';
  return signed(format_metric(change.delta, metric, { unit: !percentage })) + (percentage ? ' pts' : '');
};

// "-5%", "-0.3%", or null from 0, where a relative change means nothing
export const relative_text = ({ delta_relative }) => {
  if (delta_relative === null) return null;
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
const missed_text_of = ({ reasons, change, like_reference, fixed }, available_metrics, reference) => {
  const [first, ...rest] = reasons;
  const metric = change && metric_info(available_metrics, change.key);
  // the first reason names its metric already: "PSNR 28.1 dB, target ≥ 30 dB", then "-1.8 dB"
  const same_metric = change?.key === first.metric;
  return {
    text: missed_reason_text(first, available_metrics),
    more: [
      change && same_metric && delta_text(change, metric),
      ...rest.map(reason => missed_reason_text(reason, available_metrics)),
      like_reference && `misses ${reasons.length > 1 ? 'them' : 'it'} in ${reference} too`,
      fixed && `failed in ${reference}`,
      change && !same_metric && `${metric.short_label} ${delta_text(change, metric)}`,
    ].filter(Boolean).join(' · '),
  };
};

/**
 * { label, text, more, detail }
 * - label: the kind, "Regressed"
 * - text: what decided, in a few words that fit a tile: "PSNR -1.8 dB". '' when the label says it all.
 * - more: what else there is to know, "now misses its target ≥ 30 dB, 2 other metrics worse". '' without any.
 * - detail: `more` after the relative change, "-5%, now misses...", for places that don't show the metrics themselves.
 * `reference`: what the page calls the reference compared.
 */
export const attention_text = (attention, available_metrics, reference = 'the reference') => {
  const { kind, change, others, missed, like_reference, fixed } = attention;
  const { label: kind_label, run_label } = attention_kinds[kind];
  const label = run_label ?? kind_label;
  if (kind === 'missed') {
    const { text, more } = missed_text_of(attention, available_metrics, reference);
    return { label, text, more, detail: more };
  }
  if (kind === 'failed') return { label, text: like_reference ? `Fails in ${reference} too` : '', more: '', detail: '' };
  if (fixed) return { label: 'Fixed', text: `Failed in ${reference}`, more: '', detail: '' };
  if (!change) return { label, text: '', more: '', detail: '' };
  const metric = metric_info(available_metrics, change.key);
  const target = missed && `now misses its target ${metric.smaller_is_better ? '≤' : '≥'} ${format_metric(metric.target, metric)}`;
  const how = { regressed: 'worse', improved: 'better' }[kind] ?? 'changed';
  const more = [target, others > 0 && `${others} other metric${others === 1 ? '' : 's'} ${how}`].filter(Boolean).join(', ');
  return {
    label,
    text: `${metric.short_label} ${delta_text(change, metric)}`,
    more,
    detail: [relative_text(change), more].filter(Boolean).join(', '),
  };
};

// In one sentence, for tooltips and screen readers: "Regressed: PSNR -1.8 dB (-5%)"
export const attention_sentence = (attention, available_metrics, reference) => {
  const { label, text, detail } = attention_text(attention, available_metrics, reference);
  return `${label}${text && `: ${text}`}${detail && ` (${detail})`}`;
};
