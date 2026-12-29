import { format, median } from "../utils/numbers";

describe("format", () => {
  it.each([
    [1234.5, 3, "1,230"],
    // whole numbers in full
    [123456, 3, "123,456"],
    [-199458, 3, "-199,458"],
    [1001542, 3, "1,001,542"],
    [1234567890123, undefined, "1,234,567,890,123"],
    [2 ** 60, 3, "1.15e+18"],
    // the others with the precision asked for: exponents when they are shorter
    [99949.5, 3, "99,900"],
    [99999.5, 3, "100,000"],
    [123456.7, 3, "123,000"],
    [975599.1234, 7, "975,599.1"],
    [975599.1234, undefined, "975,599.1234"],
    [1234567.8, 3, "1.23e+6"],
    [1234567.8, 7, "1,234,568"],
    [1234567.8, 1, "1e+6"],
    [1234567.8, 0, "1,234,568"],
    [0.000123456, 3, "1.23e-4"],
    [0.00123456, 3, "0.00123"],
    [1.005, 3, "1.01"],
    [9.995, 3, "10"],
    [1.5, 3, "1.5"],
    [-0.5, 3, "-0.5"],
    [0, 3, "0"],
    [100, 3, "100"],
    [1e21, 3, "1e+21"],
    [1.5e-7, undefined, "1.5e-7"],
    [0.1 + 0.2, undefined, "0.30000000000000004"],
    [1234.5, undefined, "1,234.5"],
    [NaN, 3, "NaN"],
    [-Infinity, 3, "-Infinity"],
  ])("format(%s, {precision: %s}) = %s", (value, precision, expected) => {
    expect(format(value, { precision })).toBe(expected);
  });
});

describe("median", () => {
  it("ignores missing values", () => {
    expect(median([3, null, 1, undefined, 2])).toBe(2);
    expect(median([4, 1, 3, 2])).toBe(2.5);
    expect(median([null])).toBe(null);
  });
});
