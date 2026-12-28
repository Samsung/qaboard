import { it, expect, vi, afterEach } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";

import { renderWithProviders } from "../../../test-utils";
import TofOutputCard from "../TofOutputCard";

// Plotly doesn't run in jsdom: we only check what would be plotted (e2e/tof.spec.js draws it, and the point clouds)
vi.mock("../../../components/Plot", () => ({
  default: ({ data, layout }) => <div data-testid="plot" data-title={layout.title} data-z={JSON.stringify(data[0]?.z)} data-max={data[0]?.zmax}/>,
}));

// nor WebGL. The clouds the card loaded: { url: material }
const clouds = vi.hoisted(() => ({}));
vi.mock("../../threejs", async original => ({
  ...await original(),
  createRenderer: () => ({ domElement: document.createElement("canvas"), setSize() {}, setPixelRatio() {}, setClearColor() {}, render() {}, dispose() {}, forceContextLoss() {} }),
}));
vi.mock("../PCDLoader", async () => {
  const { BufferGeometry, Points, PointsMaterial, Vector3, Sphere } = await import("three");
  return { PCDLoader: class {
    load(url, onLoad) {
      if (url.startsWith("/s/database/no-truth")) return;   // a 404
      const cloud = new Points(new BufferGeometry(), new PointsMaterial());
      cloud.geometry.boundingSphere = new Sphere(new Vector3(0, 0, 10), 1);
      clouds[url] = cloud;
      onLoad(cloud);
    }
  } };
});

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

const show_clouds = async (test_input_path, test_input_database = "/database") => {
  for (const url of Object.keys(clouds)) delete clouds[url];
  vi.stubGlobal("fetch", vi.fn(async () => new Response("")));
  renderWithProviders(<TofOutputCard
    output_new={{ id: 1, output_dir_url: "/s/new", metrics: {}, test_input_database, test_input_path }}
    output_ref={{ id: 2, output_dir_url: "/s/ref", metrics: {} }}
  />);
  fireEvent.click(screen.getByRole("button", { name: "Show Point Cloud" }));
  await screen.findByText(/Showing new/);
  return name => Object.entries(clouds).find(([url]) => url.startsWith(name))?.[1];
};

it("shows the ground truth's point cloud over the others with G, and hides it", async () => {
  const cloud = await show_clouds("50% #1");
  const truth = cloud("/s/database/50%25%20%231/Frame");
  expect(truth.visible).toBe(false);
  fireEvent.keyPress(window, { key: "g", charCode: 103 });
  expect(truth.visible).toBe(true);
  expect(cloud("/s/new").material).toMatchObject({ transparent: true, opacity: 0.5 });
  expect(cloud("/s/ref").material).toMatchObject({ transparent: true, opacity: 0.5 });
  fireEvent.keyPress(window, { key: "g", charCode: 103 });
  expect(truth.visible).toBe(false);
  expect(cloud("/s/new").material).toMatchObject({ transparent: false, opacity: 1 });
});

it("finds the ground truth of databases written without a leading slash", async () => {
  const cloud = await show_clouds("a", "database");
  expect(cloud("/s/database/a/Frame")).toBeDefined();
});

it("does nothing with G when the frame has no ground truth", async () => {
  const cloud = await show_clouds("no-truth");
  const thrown = vi.fn(event => event.preventDefault());
  window.addEventListener("error", thrown);
  fireEvent.keyPress(window, { key: "g", charCode: 103 });
  window.removeEventListener("error", thrown);
  expect(thrown.mock.calls.map(([event]) => event.message)).toEqual([]);
  expect(cloud("/s/new").material).toMatchObject({ transparent: false, opacity: 1 });
});
