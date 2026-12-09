import { describe, expect, it } from "vitest";
import { yAxisSuffix, hasAllMetrics, queryFlag, sum, commitsInOrder, commitTicks, commitHoverText, testName } from "../evolutionAxis";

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

  it("has few ticks for many commits, the latest always", () => {
    const many = Array.from({ length: 95 }, (_, i) => commit(`c${String(i).padStart(7, "0")}`, new Date(2026, 0, 1 + i).toISOString()));
    const { tickvals } = commitTicks(many, 10);
    expect(tickvals.length).toBeLessThanOrEqual(10);
    expect(tickvals[tickvals.length - 1]).toBe(94);
  });

  it("says which commit a point is, as text", () => {
    expect(commitHoverText({ id: "abcdef123", authored_datetime: "2026-12-08T10:00:00", message: "fix <b>\nmore" })).toBe("abcdef1 · Dec 8 · fix &lt;b&gt;");
  });

  it("names tests by their input and configuration", () => {
    expect(testName("chart.txt", ["base"])).toBe("chart.txt (base)");
    expect(testName("a.jpg", ["base", { strength: 2 }])).toBe('a.jpg (base {"strength":2})');
    expect(testName("a.jpg", [])).toBe("a.jpg");
  });
});
