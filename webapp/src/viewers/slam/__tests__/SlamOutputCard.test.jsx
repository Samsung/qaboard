import { describe, it, expect, vi, afterEach } from "vitest";
import { screen, waitFor } from "@testing-library/react";

import { renderWithProviders } from "../../../test-utils";
import SlamOutputCard from "../SlamOutputCard";

// Plotly doesn't run in jsdom: we only check what would be plotted
vi.mock("../../../components/Plot", () => ({
  default: ({ data, config, layout }) => <div data-testid="plot" data-traces={data.map(t => t.name).join(",")} data-cloud={String(!!config.showSendToCloud)} data-width={layout.width} />,
}));

const poses = "t\tx\ty\tz\n0\t0\t0\t0\n1\t1\t1\t1\n2\t2\t2\t2\n";

afterEach(() => vi.unstubAllGlobals());

describe("SlamOutputCard", () => {
  it("plots the new, reference and groundtruth poses", async () => {
    const fetch = vi.fn(async () => new Response(poses, { status: 200 }));
    vi.stubGlobal("fetch", fetch);
    renderWithProviders(<SlamOutputCard
      output_new={{ output_dir_url: "/s/new", test_input_path: "a", metrics: { translation_aape: 1 } }}
      output_ref={{ output_dir_url: "/s/ref", test_input_path: "a", metrics: {} }}
    />);
    await waitFor(() => expect(screen.getAllByTestId("plot")).toHaveLength(2));
    const [plot_6dof, plot_3d] = screen.getAllByTestId("plot");
    expect(plot_6dof.dataset.traces).toBe("groundtruth,groundtruth,groundtruth,reference,reference,reference,new,new,new");
    expect(plot_3d.dataset.traces).toBe("groundtruth,reference,new");
    expect(plot_6dof.dataset.cloud).toBe("false");
    expect(fetch.mock.calls.map(([url]) => url).sort()).toEqual(["/s/new/GT_final.txt", "/s/new/camera_poses_debug.csv", "/s/ref/camera_poses_debug.csv"]);
  });

  // phones: the card is narrower than its width setting
  it("plots no wider than the room there is, the 3D view under the axes when they can't be side by side", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(poses, { status: 200 })));
    let room = 358;
    vi.stubGlobal("ResizeObserver", class { constructor(callback) { this.callback = callback; } observe() { this.callback([{ contentRect: { width: room } }]); } disconnect() {} });
    const props = { output_new: { output_dir_url: "/s/new", test_input_path: "a", metrics: { translation_aape: null } }, style: { width: '840px' } };
    const { unmount } = renderWithProviders(<SlamOutputCard {...props}/>);
    await waitFor(() => expect(screen.getAllByTestId("plot").map(plot => plot.dataset.width)).toEqual(["358", "358"]));
    unmount();
    room = 830;
    renderWithProviders(<SlamOutputCard {...props}/>);
    await waitFor(() => expect(screen.getAllByTestId("plot").map(plot => plot.dataset.width)).toEqual(["407", "407"]));
  });

  it("names the traces after what the commit page compares", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(poses, { status: 200 })));
    const labels = { new: "ISP v2", reference: "v1.4", colors: { new: { hex: "#2d72d2" }, reference: { hex: "#9752fe" } } };
    renderWithProviders(<SlamOutputCard
      output_new={{ output_dir_url: "/s/new", test_input_path: "a", metrics: { translation_aape: null } }}
      output_ref={{ output_dir_url: "/s/ref", test_input_path: "a", metrics: {} }}
      labels={labels}
    />);
    await waitFor(() => expect(screen.getAllByTestId("plot")).toHaveLength(2));
    expect(screen.getAllByTestId("plot")[1].dataset.traces).toBe("v1.4,ISP v2");
  });

  it("still shows the new poses when the other files are missing", async () => {
    vi.stubGlobal("fetch", vi.fn(async url => url.startsWith("/s/new/camera") ? new Response(poses) : new Response("", { status: 404 })));
    renderWithProviders(<SlamOutputCard
      output_new={{ output_dir_url: "/s/new", test_input_path: "a", metrics: { translation_aape: 1 } }}
      output_ref={{ output_dir_url: "/s/ref", metrics: {} }}
    />);
    await waitFor(() => expect(screen.getAllByTestId("plot")).toHaveLength(2));
    expect(screen.getAllByTestId("plot")[0].dataset.traces).toBe("new,new,new");
  });
});
