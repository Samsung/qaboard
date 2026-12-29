// Which changes are within a metric's tolerance, like for the server (tests/test_tolerance.py)
import fixture from "../../../../tests/fixtures/tolerance.json";
import { clean_tolerance, within_tolerance } from "../tolerance";

test.each(fixture.cleaned)('clean %j', (value, expected) => {
  expect(clean_tolerance(value)).toBe(expected);
});

test.each(fixture.changes)('$what', ({ new: value, ref, within, what: _what, ...metric }) => {
  expect(within_tolerance(value, ref, metric)).toBe(within);
});

test('no definition', () => expect(within_tolerance(1, 1, undefined)).toBe(false));
