/**
 * Whether tests moved one way more than coin tosses would.
 * Run with: cd webapp && npx vitest run src/utils/__tests__/signTest.test.js
 */
import { sign_test, could_be_chance, min_sign_test } from '../signTest';

describe('sign_test', () => {
  it('is the exact two-sided test, like qaboard/evidence_base.py', () => {
    expect(sign_test(3, 3)).toBe(1);
    expect(sign_test(10, 0)).toBeCloseTo(2 / 1024, 12);
    expect(sign_test(3, 1)).toBeCloseTo(0.625, 12);
    expect(sign_test(1, 3)).toBeCloseTo(0.625, 12);
    // exact sums of math.comb, in Python
    expect(sign_test(230, 170)).toBeCloseTo(0.0031290161, 9);
    // thousands of tests: 2^-n is 0
    expect(sign_test(10100, 9900)).toBeCloseTo(0.15938343, 7);
    expect(sign_test(0, 0)).toBeNull();
  });

  it('says what could be chance', () => {
    expect(could_be_chance(4, 3)).toBe(true);
    expect(could_be_chance(5, 1)).toBe(true);
    expect(could_be_chance(6, 0)).toBe(false);
    expect(could_be_chance(1, 9)).toBe(false);
  });

  it("says nothing when there are too few tests to ever say anything else", () => {
    // nothing moved, e.g. deterministic results, or few tests did
    for (const [better, worse] of [[0, 0], [1, 0], [0, 1], [1, 2], [0, 5]]) {
      expect(could_be_chance(better, worse)).toBe(false);
    }
    // the first number of tests that can: MIN_SIGN_TEST in qaboard/evidence_base.py
    expect(sign_test(0, min_sign_test - 1)).toBeGreaterThan(0.05);
    expect(sign_test(0, min_sign_test)).toBeLessThan(0.05);
  });
});
