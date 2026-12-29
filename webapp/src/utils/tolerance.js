// @ts-check
// How much a metric may change, written the same way for its tolerance and for the quality gate's limits:
// - "2%": relative to the reference's value
// - "0.1 dB": in the unit we show, `suffix`, after `scale`. "2 pts" for a metric in %, since 2% is relative
// - 0.05: in the metric's own unit, a value like those runs return (before `scale`), like `target`. Never a percentage
// A metric's tolerance: how much it may change before anyone cares. Smaller changes are neither better nor worse:
// change_direction in compare.js decides it for every view.
// The server and `qa` have the same rule, qaboard/tolerance.py, tested on tests/fixtures/tolerance.json.
// Design: "Tolerance, not noise" in docs/rfcs/metrics.md
import { is_number } from './types';

/** @import { MetricDefinition } from "../api/schema" */

const rounding = 1e-9;
// Percentages change by points
const points = ['pts', 'pt', 'points', 'point'];

// "5%" is [5, '%'], "1 dB" is [1, 'dB'], "0.05" is [0.05, '']. null when it isn't a number and a unit
/** @type {(text: string) => [number, string] | null} */
const split_unit = text => {
  const match = /^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*(\D.*?)?\s*$/.exec(text);
  return match && [Number(match[1]), match[2] ?? ''];
};

// "2%", "1 dB" or 0.05 as the server keeps them, null when it isn't a tolerance. Numbers as texts are read as numbers.
/** @type {(value: unknown) => string | number | null} */
export const clean_tolerance = value => {
  if (typeof value === 'string') {
    const [number, unit] = split_unit(value) ?? [NaN, ''];
    if (!Number.isFinite(number) || number < 0 || (unit.includes('%') && unit !== '%')) return null;
    return unit === '' ? number : `${Number(number.toPrecision(6))}${unit === '%' ? unit : ` ${unit}`}`;
  }
  return is_number(value) && value >= 0 ? value : null;
};

// What it allows: { relative: 0.02 } for "2%", else { absolute } as runs return the metric. null when it doesn't read,
// or when it's in another unit than the metric's
/** @type {(value: unknown, metric?: MetricDefinition | null) => { absolute: number, relative?: undefined } | { relative: number, absolute?: undefined } | null} */
export const allowed_change = (value, metric) => {
  const cleaned = clean_tolerance(value);
  if (cleaned === null) return null;
  if (is_number(cleaned)) return { absolute: cleaned };
  const [number, unit] = /** @type {[number, string]} */ (split_unit(cleaned));
  if (unit === '%') return { relative: number / 100 };
  const suffix = (metric?.suffix ?? '').trim();
  if (unit !== suffix && !(suffix === '%' && points.includes(unit))) return null;
  return { absolute: number / Math.abs(/** @type {MetricDefinition} it has this unit */ (metric).scale || 1) };
};

/** @type {(metric?: MetricDefinition | null) => boolean} */
export const has_tolerance = metric => metric?.tolerance !== undefined && allowed_change(metric.tolerance, metric) !== null;

// Whether the change is too small to matter. false without a tolerance, whatever the change.
/** @type {(value: unknown, ref_value: unknown, metric?: MetricDefinition | null) => boolean} */
export const within_tolerance = (value, ref_value, metric) => {
  if (metric?.tolerance === undefined || !is_number(value) || !is_number(ref_value)) return false;
  const allowed = allowed_change(metric.tolerance, metric);
  if (allowed === null) return false;
  const most = allowed.absolute ?? allowed.relative * Math.abs(ref_value);
  return Math.abs(value - ref_value) <= most + rounding * Math.max(Math.abs(value), Math.abs(ref_value));
};
