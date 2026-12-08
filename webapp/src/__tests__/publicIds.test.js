import { describe, expect, test } from 'vitest';
import { ref, is_ref, parse_ref, is_named } from '../publicIds';
import { milestone_path, milestone_id_from_path, comparison_path } from '../milestones/api';

describe('public ids', () => {
  test('links prefer the public id, and fall back on the integer id of older rows and servers', () => {
    expect(ref({ id: 12, public_id: 'abcdefgh234567ab' })).toBe('abcdefgh234567ab');
    expect(ref({ id: 12, public_id: null })).toBe(12);
    expect(ref({ id: 12 })).toBe(12);
    expect(ref(null)).toBe(undefined);
  });

  test('URLs take both ids', () => {
    expect(is_ref('12')).toBe(true);
    expect(is_ref(12)).toBe(true);
    expect(is_ref('abcdefgh234567ab')).toBe(true);
    expect(is_ref('abcdefgh234567a1')).toBe(false);
    expect(is_ref('ABCDEFGH234567AB')).toBe(false);
    expect(is_ref(undefined)).toBe(false);
    expect(parse_ref('12')).toBe(12);
    expect(parse_ref('abcdefgh234567ab')).toBe('abcdefgh234567ab');
    expect(parse_ref('nope')).toBe(null);
  });

  test('rows are found by either id', () => {
    const row = { id: 12, public_id: 'abcdefgh234567ab' };
    expect(is_named(row, 12)).toBe(true);
    expect(is_named(row, '12')).toBe(true);
    expect(is_named(row, 'abcdefgh234567ab')).toBe(true);
    expect(is_named(row, 13)).toBe(false);
    expect(is_named(row, null)).toBe(false);
  });

  test('milestone links use their number in the project, else the public id, and old links keep working', () => {
    const last = path => path.split('/').pop();
    expect(milestone_path({ id: 12, public_id: 'abcdefgh234567ab', number: 3, slug: 'v1', project: 'p' })).toBe('/p/milestone/3-v1');
    expect(comparison_path({ id: 12, number: 3, slug: 'v1', project: 'p' }, [{ id: 13, number: 4, slug: 'v2', project: 'p' }, { id: 14, public_id: 'bbbbbbbbbbbbbbbb', number: 1, slug: '', project: 'other' }]))
      .toBe('/p/milestone/3-v1?vs=4-v2&vs=bbbbbbbbbbbbbbbb');
    // saved by an older server, without a number
    const path = milestone_path({ id: 12, public_id: 'abcdefgh234567ab', number: null, slug: 'v1', project: 'p' });
    expect(path).toBe('/p/milestone/abcdefgh234567ab-v1');
    expect(milestone_id_from_path(last(path))).toBe('abcdefgh234567ab');
    // a public id that starts with digits
    expect(milestone_id_from_path('2345abcdefgh2345-v1')).toBe('2345abcdefgh2345');
    expect(milestone_id_from_path(last(milestone_path({ id: 12, slug: 'v1', project: 'p' })))).toBe(12);
  });
});
