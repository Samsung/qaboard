import { it, expect, vi, afterEach } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";

import { renderWithProviders } from "../../../test-utils";
import TofOutputCard from "../TofOutputCard";

// Plotly doesn't run in jsdom: we only check what would be plotted (e2e/tof.spec.js draws it, and the point clouds)
vi.mock("../../../components/Plot", () => ({
  default: ({ data, layout }) => <div data-testid="plot" data-title={layout.title} data-z={JSON.stringify(data[0]?.z)} data-max={data[0]?.zmax}/>,
}));

afterEach(() => vi.unstubAllGlobals());

const depth = values => [...values, "width=2", "height=1"].join("\n");

it("shows the new run's heatmap and the reference's when their files come back together", async () => {
  vi.stubGlobal("fetch", vi.fn(async url => new Response(depth(url.startsWith("/s/new") ? [1, 2] : [3, 4]))));
  renderWithProviders(<TofOutputCard
    output_new={{ id: 1, output_dir_url: "/s/new", metrics: {} }}
    output_ref={{ id: 2, output_dir_url: "/s/ref", metrics: {} }}
  />);
  fireEvent.click(screen.getByRole("button", { name: "Show heatmap" }));
  await waitFor(() => expect(screen.getByTestId("plot").dataset.z).toBe("[[1,2]]"));
  // the scale is the new run's
  expect(screen.getByTestId("plot").dataset.max).toBe("2");
  fireEvent.keyPress(window, { key: "r", charCode: 114 });
  await waitFor(() => expect(screen.getByTestId("plot").dataset.z).toBe("[[3,4]]"));
  expect(screen.getByTestId("plot").dataset.title).toBe("depth @reference");
});
