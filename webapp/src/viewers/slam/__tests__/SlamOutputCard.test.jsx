import { describe, it, expect, vi, afterEach } from "vitest";
import { screen, waitFor } from "@testing-library/react";

import { renderWithProviders } from "../../../test-utils";
import SlamOutputCard, { groundtruth_path, scene3d } from "../SlamOutputCard";

// Plotly doesn't run in jsdom: we only check what would be plotted
vi.mock("../../../components/Plot", () => ({
  usePreloadPlotly: () => {},
  default: ({ data, config, layout }) => <div data-testid="plot" data-traces={data.map(t => t.name).join(",")} data-cloud={String(!!config.showSendToCloud)} data-width={layout.width} data-layout={JSON.stringify(layout)} data-legend={data.filter(t => t.showlegend).length} />,
}));

vi.mock("../../textViewer", () => ({ default: ({ path }) => <div>{path} as text</div> }));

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

  it("names each axis above it, apart from the others, and each run once", async () => {
    const columns = ["x", "y", "z", "throttle", "speed_down"];
    vi.stubGlobal("fetch", vi.fn(async () => new Response(`t\t${columns.join("\t")}\n0\t0\t0\t0\t0\t0\n1\t1\t1\t1\t1\t1\n2\t2\t2\t2\t2\t2\n`)));
    renderWithProviders(<SlamOutputCard
      output_new={{ output_dir_url: "/s/new", test_input_path: "a", metrics: { translation_aape: null } }}
      output_ref={{ output_dir_url: "/s/ref", test_input_path: "a", metrics: {} }}
    />);
    await waitFor(() => expect(screen.getAllByTestId("plot")).toHaveLength(2));
    const [plot] = screen.getAllByTestId("plot");
    const layout = JSON.parse(plot.dataset.layout);
    expect(layout.annotations.map(note => note.text)).toEqual(columns);
    const domains = columns.map((_, i) => layout[`yaxis${i === 0 ? "" : i + 1}`].domain);
    domains.slice(1).forEach(([start], i) => expect(start - domains[i][1]).toBeGreaterThan(0.03));
    expect(plot.dataset.legend).toBe("2");
  });

  it("keeps some width to a path that climbs, with one scale on x and y", () => {
    const { aspectratio } = scene3d([{ x: [0, 100], y: [0, 50], z: [0, 3000] }]);
    expect(aspectratio).toEqual({ x: 0.4, y: 0.2, z: 1 });
    expect(scene3d([{ x: [0, 100], y: [0, 50], z: [0, 2] }]).aspectratio).toEqual({ x: 1, y: 0.5, z: 0.25 });
  });

  it("looks from as far as it takes to see the box whole", () => {
    // whether the corners are in what Plotly's camera sees, 45° high
    const sees = traces => {
      const { aspectratio: size, camera: { eye } } = scene3d(traces);
      const distance = Math.hypot(eye.x, eye.y, eye.z), across = Math.hypot(eye.x, eye.y);
      const [x, y, z] = [eye.x, eye.y, eye.z].map(v => v / distance), h = across / distance;
      return [-0.5, 0.5].flatMap(i => [-0.5, 0.5].flatMap(j => [-0.5, 0.5].map(k => [i * size.x, j * size.y, k * size.z]))).every(([a, b, c]) => {
        const depth = distance - (a * x + b * y + c * z);
        const right = (-y * a + x * b) / h, up = (-z * x * a - z * y * b) / h + h * c;
        return Math.max(Math.abs(right), Math.abs(up)) < depth * Math.tan(Math.PI / 8);
      });
    };
    // KITTI's poses: x to the right, y down, z forward
    expect(sees([{ x: [-300, 300], y: [-2, 2], z: [0, 600] }])).toBe(true);
    expect(sees([{ x: [0, 100], y: [0, 100], z: [0, 2] }])).toBe(true);
    expect(sees([{ x: [0, 100], y: [0, 100], z: [0, 100] }])).toBe(true);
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

  it("opens .tum files with the ground truth next to them, or as text when they aren't trajectories", async () => {
    const tum = "# timestamp tx ty tz qx qy qz qw\n1403636580 0 0 0 0 0 0 1\n1403636581 1 0 0 0 0 0 1\n";
    const fetch = vi.fn(async () => new Response(tum));
    vi.stubGlobal("fetch", fetch);
    const props = {
      path: "estimate.tum", path_ref: "old.tum", fallback_to_text: true,
      output_new: { output_dir_url: "/s/new", metrics: {} }, output_ref: { output_dir_url: "/s/ref", metrics: {} },
      manifests: { new: { "estimate.tum": {}, "truth.tum": {} } },
    };
    const { unmount } = renderWithProviders(<SlamOutputCard {...props}/>);
    await waitFor(() => expect(screen.getAllByTestId("plot")).toHaveLength(2));
    expect(screen.getAllByTestId("plot")[1].dataset.traces).toBe("groundtruth,reference,new");
    expect(fetch.mock.calls.map(([url]) => url).sort()).toEqual(["/s/new/estimate.tum", "/s/new/truth.tum", "/s/ref/old.tum"]);
    unmount();

    vi.stubGlobal("fetch", vi.fn(async () => new Response("Notes about Munich")));
    renderWithProviders(<SlamOutputCard {...props} output_new={{ output_dir_url: "/s/other", metrics: {} }} output_ref={undefined}/>);
    expect(await screen.findByText("estimate.tum as text")).toBeInTheDocument();
    expect(screen.queryByTestId("plot")).not.toBeInTheDocument();
  });

  it("finds the ground truth", () => {
    const files = Object.fromEntries(["a/estimate.tum", "a/gt.txt", "a/loop_gt.tum", "b/estimate.tum", "b/growth.tum", "b/more/truth.tum", "GT_final.txt"].map(name => [name, {}]));
    const of = (path, options) => groundtruth_path({ path, files, ...options });
    expect(of("a/estimate.tum")).toBe("a/loop_gt.tum");
    expect(of("a/loop_gt.tum")).toBeUndefined();
    expect(of("b/estimate.tum")).toBe("GT_final.txt");
    expect(of("a/estimate.tum", { path_groundtruth: "a/gt.txt" })).toBe("a/gt.txt");
    expect(of("a/estimate.tum", { path_groundtruth: "nowhere.txt" })).toBeUndefined();
    expect(groundtruth_path({ path: "poses.tsv", files: { "poses.tsv": {} } })).toBeUndefined();
    // the list of files isn't there
    expect(groundtruth_path({ path: "poses.tsv" })).toBe("GT_final.txt");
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
