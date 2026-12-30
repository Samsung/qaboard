import { describe, it, expect } from 'vitest';
import { annotations_change, change_words } from '../annotationsChange';
// shared with Python: tests/test_run_annotations.py
import cases from '../../../../tests/fixtures/annotations-change.json';

describe('annotations_change', () => {
  it.each(cases)('$name', ({ run, reference, change, words }) => {
    const found = annotations_change(run, reference);
    expect(found).toEqual(change);
    expect(found ? change_words(found) : undefined).toBe(words);
  });
  it('says nothing without a reference run', () => expect(annotations_change(cases[1].run, undefined)).toBe(null));
});
