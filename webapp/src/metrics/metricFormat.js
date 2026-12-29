// @ts-check
// Metrics' values and changes, as text
import { Intent } from "@blueprintjs/core";

import { format } from "../utils/numbers";
import { change_direction } from "../utils/compare";
import { format_fixed } from "./metricsTable/stats";
import { shown_metric_keys } from "./keyMetrics";

/** @import { MetricDefinition } from "../api/schema" */
/** @import { Change, Metrics } from "../api/types" */

// What isn't a number is given back as it is
/** @type {(value: any, metric?: MetricDefinition | null) => any} */
export const metric_formatter = (value, metric) => {
  if (isNaN(value)) {
    return value
  }
  // 3 significant digits by default
  return format(value, {precision: metric?.precision ?? 3})
}
// A metric's value as cards and tables show it: scaled, with the metric's precision, or the `decimals` of its column
// so that numbers line up, and its unit unless `unit` is false
/** @type {(value: number, metric: MetricDefinition, options?: { decimals?: number | null, unit?: boolean }) => string} */
export const format_metric = (value, metric, { decimals, unit = true } = {}) => {
  const scaled = value * (metric.scale ?? 1);
  const text = decimals === undefined ? metric_formatter(scaled, metric) : format_fixed(scaled, decimals, /** @param {number} v */ v => metric_formatter(v, metric));
  return unit ? `${text}${metric.suffix ?? ''}` : text;
};
// A change in the metric's unit: "-1.8 dB". Percentages change by points: "+5% (+80%)" would be two different things.
/** @type {(text: string) => string} */
export const signed = text => text.startsWith('-') ? text : `+${text}`;
/** @type {(delta: number, metric: MetricDefinition) => string} */
export const delta_text = (delta, metric) => {
  const percentage = metric.suffix?.trim() === '%';
  return signed(format_metric(delta, metric, { unit: !percentage })) + (percentage ? ' pts' : '');
};
// A metric's tolerance: "2%" of the reference's value, "0.05 dB". In percentages, points: "0.5%" would be relative
/** @type {(metric: MetricDefinition) => string} */
export const tolerance_text = metric => {
  if (typeof metric.tolerance === 'string' && !Number.isFinite(Number(metric.tolerance))) return metric.tolerance;
  const is_percentage = metric.suffix?.trim() === '%';
  return format_metric(Number(metric.tolerance), metric, { unit: !is_percentage }) + (is_percentage ? ' pts' : '');
};
export const percent_formatter = new Intl.NumberFormat("en-US", {
  style: "decimal",
  minimumFractionDigits: 0,
  maximumFractionDigits: 0
});

// Next to a value, where the change in percent says nothing ("+520,481%"): what it changed from
/** @type {(value_ref: number, metric: MetricDefinition, options?: Parameters<typeof format_metric>[2]) => string} */
export const from_text = (value_ref, metric, options) => `from ${format_metric(value_ref, metric, options)}`;

// For metrics that don't say which way is better, e.g. those that were not declared
export const direction_unknown = "QA-Board doesn't know if higher or lower values are better: it shows changes in neutral colors.";
/** @type {(metric: MetricDefinition) => boolean} */
export const is_direction_unknown = metric => metric.smaller_is_better === null;
// In a sentence, for tooltips. A guess says how to correct it
/** @type {(metric: MetricDefinition) => string} */
export const better_when = metric => `${metric.smaller_is_better ? 'Lower' : 'Higher'} is better${metric.direction_guessed
  ? ": QA-Board guesses it from the metric's name. If it's wrong, say it in your code or on the project's Quality page." : '.'}`;

// What fits in a tag: numbers, texts, badges ({text}). Not null (the run could not compute it, e.g. NaN), nor data that
// some viewers read from the metrics, like a value per frame
/** @type {(metrics: Record<string, any> | null | undefined, key: string) => boolean} */
export const has_value = (metrics, key) => {
  const value = metrics?.[key];
  return typeof value === 'object' ? !!value?.text : value !== undefined && value !== '';
};

// The metrics run cards show: those the project chose, else the run's first few, declared or not
/** @type {(metrics: Partial<Metrics> | null | undefined, metrics_new: Record<string, any>) => string[]} */
export const card_metric_keys = (metrics, metrics_new) => shown_metric_keys(metrics, new Set(Object.keys(metrics_new).filter(key => has_value(metrics_new, key))), 6);

// e.g. "+3%", and "0%" for tiny changes, not "-0%"
/** @type {(delta_relative: number) => string} */
export const format_delta = delta_relative => {
  const percent = 100 * delta_relative;
  if (Math.abs(percent) < 0.5) return "0%";
  return `${percent > 0 ? "+" : ""}${percent_formatter.format(percent)}%`;
};

/** @type {(change: Change, metric: MetricDefinition) => Intent | undefined} */
// @ts-expect-error Blueprint has no Intent.DEFAULT: undefined, which draws no color either
export const change_intent = (change, metric) => (/** @type {Record<string, Intent>} */ ({ better: Intent.SUCCESS, worse: Intent.DANGER }))[change_direction(change, metric)] ?? Intent.DEFAULT;
