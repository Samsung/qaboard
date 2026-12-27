import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { StatusTag } from "../StatusTag";

describe("StatusTag", () => {
  it("says why a run misses its targets, with the values as elsewhere on the page", () => {
    const output = { missed: [{ reason: "no face found" }, { metric: "psnr", value: 28.123456, target: 30, smaller_is_better: false }] };
    render(<StatusTag output={output} available_metrics={{ psnr: { label: "PSNR", short_label: "PSNR", suffix: "dB", smaller_is_better: false } }}/>);
    expect(screen.getByTitle(/^Misses its targets: no face found · PSNR 28\.1/)).toBeInTheDocument();
    expect(screen.queryByTitle("Succeeded")).toBeNull();
  });

  it("only says that a run failed when it did", () => {
    render(<StatusTag output={{ is_failed: true, missed: [{ reason: "no face found" }] }}/>);
    expect(screen.getByTitle("Failed")).toBeInTheDocument();
    expect(screen.queryByTitle(/targets/)).toBeNull();
  });
});
