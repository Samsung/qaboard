import { compare_data, is_same_data, same_pixels_only } from "../utils/sameData";

// The viewers show one image when the pixels are the same: say when `qa check-bit-accuracy`, which compares the
// files, wouldn't call them identical
describe("same data", () => {
  const image = (md5, md5_data) => ({ md5, md5_data, st_size: 1 });

  it("compares the pixels of images when both have their hash", () => {
    expect(is_same_data("a.png", image("1", "p"), image("2", "p"))).toBe(true);
    expect(is_same_data("a.png", image("1", "p"), image("1", "q"))).toBe(false);
    expect(is_same_data("a.png", image("1"), image("1", "p"))).toBe(true);
    expect(is_same_data("a.png", image("1"), image("2", "p"))).toBe(false);
  });

  it("never calls files without a hash the same", () => {
    // runs kept in a project's bucket: their manifests have sizes only
    expect(is_same_data("a.png", { st_size: 1 }, { st_size: 1 })).toBe(false);
    expect(is_same_data("a.mp4", { st_size: 1 }, { st_size: 2 })).toBe(false);
    expect(is_same_data("a.mp4", { md5: "1", st_size: 1 }, { st_size: 1 })).toBe(false);
    expect(is_same_data("a.hex", { width: 2, height: 2 }, { width: 2, height: 2 })).toBe(false);
    expect(is_same_data("a.hex", { width: 2, md5_data: "p" }, { width: 2, md5_data: "p" })).toBe(true);
    expect(is_same_data("a.hex", { width: 2, md5: "1" }, { width: 2, md5: "1" })).toBe(true);
  });

  it("says when it can't tell, instead of different or the same", () => {
    const sizes = { st_size: 1 };
    const hashed = { st_size: 1, md5: "1" };
    for (const path of ["a.png", "a.hex", "a.raw", "a.txt"]) {
      expect(compare_data(path, sizes, sizes)).toBe("unknown");
      expect(compare_data(path, sizes, hashed)).toBe("unknown");
      expect(compare_data(path, hashed, hashed)).toBe("same");
      expect(compare_data(path, hashed, { ...hashed, md5: "2" })).toBe("different");
    }
    // another size: another content, but .hex files' footers can change
    expect(compare_data("a.png", sizes, { st_size: 2 })).toBe("different");
    expect(compare_data("a.hex", sizes, { st_size: 2 })).toBe("unknown");
    expect(compare_data("a.hex", { width: 1 }, { width: 2 })).toBe("different");
  });

  it("compares the artifacts sent to the server, by their sha256", () => {
    const sent = sha256 => ({ st_size: 1, sha256 });
    expect(compare_data("net.onnx", sent("1"), sent("1"))).toBe("same");
    expect(compare_data("net.onnx", sent("1"), sent("2"))).toBe("different");
    expect(compare_data("a.hex", sent("1"), sent("1"))).toBe("same");
    // the other commit's are in a shared storage: two hashes that can't be compared
    expect(compare_data("net.onnx", sent("1"), { st_size: 1, md5: "1" })).toBe("unknown");
    expect(compare_data("net.onnx", sent("1"), { st_size: 2, md5: "1" })).toBe("different");
  });

  it("says when only the pixels are the same", () => {
    expect(same_pixels_only("a.png", image("1", "p"), image("2", "p"))).toBe(true);
    expect(same_pixels_only("a.png", image("1", "p"), image("1", "p"))).toBe(false);
    expect(same_pixels_only("a.png", image("1"), image("2"))).toBe(false);
    expect(same_pixels_only("a.png", image("1", "p"), image("2", "q"))).toBe(false);
    expect(same_pixels_only("a.png", image("1", "p"), undefined)).toBe(false);
    // .hex files: qa compares their attributes too, like the web app
    expect(same_pixels_only("a.hex", image("1", "p"), image("2", "p"))).toBe(false);
  });
});
