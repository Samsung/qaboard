import { describe, expect, it } from "vitest";
import { yAxisSuffix, hasAllMetrics, queryFlag, sum, commitsInOrder, commitTicks, commitHoverText, testName, rangeWithoutEarlyOutliers, targetFits } from "../evolutionAxis";

describe("the y axis of a metric over commits", () => {
  it("shows the metric's unit", () => {
    expect(yAxisSuffix({ suffix: " ms" }, false)).toBe(" ms");
    expect(yAxisSuffix({}, false)).toBe("");
    expect(yAxisSuffix(undefined, false)).toBe("");
  });

  it("has no unit relative to the first commit (@100)", () => {
    expect(yAxisSuffix({ suffix: " ms" }, true)).toBe("");
  });
});

describe("the commits a branch chart shows", () => {
  const commit = aggregated => ({ batches: { default: { aggregated_metrics: aggregated } } });

  it("keeps the commits whose batch has every metric", () => {
    expect(hasAllMetrics(commit({ p99_median: 3, cpu_median: 0 }), "default", ["p99", "cpu"], "median")).toBe(true);
  });

  it("leaves out the commits without a metric, or without the batch", () => {
    expect(hasAllMetrics(commit({ p99_median: 3 }), "default", ["p99", "cpu"], "median")).toBe(false);
    expect(hasAllMetrics(commit({ p99_median: null }), "default", ["p99"], "median")).toBe(false);
    expect(hasAllMetrics(commit({ p99_average: 3 }), "default", ["p99"], "median")).toBe(false);
    expect(hasAllMetrics(commit({ p99_median: 3 }), "nightly", ["p99"], "median")).toBe(false);
  });
});

describe("the chart's options in the URL", () => {
  const params = query => new URLSearchParams(query);

  it("follow the URL", () => {
    expect(queryFlag(params("breakdown_per_test=false"), "breakdown_per_test", true)).toBe(false);
    expect(queryFlag(params("breakdown_per_test=true"), "breakdown_per_test", false)).toBe(true);
    expect(queryFlag(params("relative=False"), "relative", true)).toBe(false);
  });

  it("have their default when the URL doesn't say", () => {
    expect(queryFlag(params(""), "breakdown_per_test", true)).toBe(true);
    expect(queryFlag(params("relative=true"), "breakdown_per_test", undefined)).toBe(false);
  });
});

describe("the sum of a metric over a batch's runs", () => {
  it("adds up the numbers, e.g. the tests of each suite", () => {
    expect(sum([120, 35, 7])).toBe(162);
    expect(sum([0, 0])).toBe(0);
  });

  it("leaves out what isn't a number, and has no sum without numbers", () => {
    expect(sum([3, undefined, null, NaN, "4"])).toBe(3);
    expect(sum([])).toBe(null);
    expect(sum([undefined])).toBe(null);
  });
});

describe("the x axis of a metric over commits", () => {
  const commit = (id, date) => ({ id, authored_datetime: date });
  const commits = [
    commit("ddddddd4", "2026-12-08T11:00:00"),
    commit("aaaaaaa1", "2026-12-07T12:00:00"),
    commit("ccccccc3", "2026-12-08T10:00:00"),
    commit("bbbbbbb2", "2026-12-08T09:00:00"),
  ];

  it("puts the commits one after the other, oldest first", () => {
    const { sorted, position } = commitsInOrder(commits);
    expect(sorted.map(c => c.id)).toEqual(["aaaaaaa1", "bbbbbbb2", "ccccccc3", "ddddddd4"]);
    expect(position.get("ddddddd4")).toBe(3);
  });

  it("labels a commit by its day, or its hash when the tick before is on the same day", () => {
    const { sorted } = commitsInOrder(commits);
    expect(commitTicks(sorted)).toEqual({ tickvals: [0, 1, 2, 3], ticktext: ["Dec 7", "Dec 8", "ccccccc", "ddddddd"] });
  });

  it("says the year when the commits cover several", () => {
    const years = [commit("aaaaaaa1", "2024-11-07T12:00:00"), commit("bbbbbbb2", "2025-01-08T09:00:00")];
    expect(commitTicks(years).ticktext).toEqual(["Nov 7, 2024", "Jan 8, 2025"]);
  });

  it("has few ticks for many commits, the latest always", () => {
    const many = Array.from({ length: 95 }, (_, i) => commit(`c${String(i).padStart(7, "0")}`, new Date(2026, 0, 1 + i).toISOString()));
    const { tickvals } = commitTicks(many, 10);
    expect(tickvals.length).toBeLessThanOrEqual(10);
    expect(tickvals[tickvals.length - 1]).toBe(94);
  });

  it("says which commit a point is, as text", () => {
    expect(commitHoverText({ id: "abcdef123", authored_datetime: "2026-12-08T10:00:00", message: "fix <b>\nmore" })).toBe("abcdef1 · Dec 8, 2026 · fix &lt;b&gt;");
  });

  it("names tests by their input and configuration", () => {
    expect(testName("chart.txt", ["base"])).toBe("chart.txt (base)");
    expect(testName("a.jpg", ["base", { strength: 2 }])).toBe('a.jpg (base {"strength":2})');
    expect(testName("a.jpg", [])).toBe("a.jpg");
  });
});

describe("the y axis when the first commits have extreme values", () => {
  const series = values => values.map((value, position) => [position, value]);
  const steady = Array.from({ length: 30 }, (_, i) => 3 + (i % 5) * 0.4); // 3 to 4.6
  const range_of = values => rangeWithoutEarlyOutliers([series(values)])?.range ?? null;

  it("leaves out one or two early outliers, that would flatten the rest", () => {
    const [low, high] = range_of([1240, 900, ...steady]);
    expect(low).toBeCloseTo(2.84);
    expect(high).toBeCloseTo(4.76);
    // an outlier in the first commits, not the very first
    expect(range_of([3.2, 1240, ...steady])[1]).toBeCloseTo(4.76);
    // one far above the other
    expect(range_of([1240, 40, ...steady])[1]).toBeCloseTo(4.76);
    // below too: a score that was broken at first
    expect(range_of([0, ...Array.from({ length: 30 }, (_, i) => 94 + (i % 4) * 0.5)])[0]).toBeCloseTo(93.85);
  });

  it("never leaves out a spike after the first commits", () => {
    expect(range_of([...steady, 1240])).toBe(null);
    expect(range_of([...steady, 1240, 3.4])).toBe(null);
    expect(range_of([...steady.slice(0, 10), 1240, ...steady.slice(10)])).toBe(null);
    // it comes back to where it was at first: both are shown
    expect(range_of([1240, ...steady, 1240])).toBe(null);
    // an early outlier and a smaller spike: the spike decides the range
    expect(range_of([1240, ...steady, 30])[1]).toBeCloseTo(32.7);
  });

  it("keeps the automatic range of what reads well with it", () => {
    expect(range_of(steady)).toBe(null);
    expect(range_of(Array(30).fill(4))).toBe(null);
    // nothing to read in the rest
    expect(range_of([1240, ...Array(30).fill(4)])).toBe(null);
    // slow at first, for a while: an improvement, not outliers
    expect(range_of([...Array(8).fill(1240), ...steady])).toBe(null);
    // a trend
    expect(range_of(Array.from({ length: 30 }, (_, i) => 1000 / (i + 1)))).toBe(null);
    // too few commits to tell
    expect(range_of([1240, 3, 4, 3, 5])).toBe(null);
    expect(range_of([])).toBe(null);
    expect(range_of([1240, null, NaN, ...steady])[1]).toBeCloseTo(4.76);
  });

  it("works with negative values, and keeps 0 at the bottom of those that can't be", () => {
    const [low, high] = range_of([-800, ...Array.from({ length: 30 }, (_, i) => -2 + (i % 5))]);
    expect([low, high]).toEqual([-2.4, 2.4]);
    expect(range_of([500, ...Array.from({ length: 30 }, (_, i) => i % 5)])).toEqual([0, 4.4]);
  });

  it("looks at every line of the chart, by commit", () => {
    // another batch's or test's line has other values, and starts later
    const other = Array.from({ length: 25 }, (_, i) => [i + 5, 20 + (i % 3)]);
    const { range, left_out } = rangeWithoutEarlyOutliers([series([1240, 900, ...steady]), other]);
    expect(range[1]).toBeCloseTo(22 + 1.9);
    expect(left_out).toEqual({ commits: 2, value: 1240 });
    // the target stays in the range
    expect(rangeWithoutEarlyOutliers([series([1240, 900, ...steady])], [10]).range[1]).toBeCloseTo(10.7);
    expect(rangeWithoutEarlyOutliers([series([1240, 900, ...steady])], [1000])).toBe(null);
  });
});

describe('targetFits', () => {
  const values = [[[0, 1180], [1, 1240], [2, null]]];
  it('leaves the values a fifth of the height', () => {
    expect(targetFits(values, 1200)).toBe(true);
    expect(targetFits(values, 1000)).toBe(true);
    expect(targetFits(values, 930)).toBe(false);
    expect(targetFits(values, 10)).toBe(false);
  });
  it('reads distances like the scale does', () => {
    const orders = [[[0, 1], [1, 100]]];
    expect(targetFits(orders, 5000)).toBe(false);
    expect(targetFits(orders, 5000, { is_log: true })).toBe(true);
    // a log scale can't show it
    expect(targetFits(orders, 0, { is_log: true })).toBe(false);
  });
  it('fits with values that are all the same, or without any', () => {
    expect(targetFits([[[0, 1200], [1, 1200]]], 10)).toBe(true);
    expect(targetFits([], 10)).toBe(true);
  });
});
