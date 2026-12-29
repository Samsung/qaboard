import { describe, expect, it } from "vitest";
import { is_running, run_status } from "../runStatus";

describe("run_status", () => {
  it("reads a run's status", () => {
    expect(run_status({ is_pending: true, is_running: true })).toBe("running");
    expect(run_status({ is_pending: true, is_running: false })).toBe("pending");
    expect(run_status({ is_failed: true })).toBe("failed");
    expect(run_status({})).toBe("succeeded");
  });

  it("says when a run worked and misses its targets", () => {
    const missed = [{ reason: "too dark" }];
    expect(run_status({ missed })).toBe("missed");
    expect(run_status({ missed: null })).toBe("succeeded");
    // it's failed, or not finished, whatever it misses
    expect(run_status({ missed, is_failed: true })).toBe("failed");
    expect(run_status({ missed, is_pending: true })).toBe("pending");
  });

  it("doesn't count runs that ended as running", () => {
    // older servers' Batch.stop() left them running: they'd spin and be polled forever
    const stopped = { is_pending: false, is_running: true, is_failed: true };
    expect(is_running(stopped)).toBe(false);
    expect(run_status(stopped)).toBe("failed");
    expect(run_status({ is_pending: false, is_running: true })).toBe("succeeded");
    expect(is_running(undefined)).toBe(false);
  });
});
