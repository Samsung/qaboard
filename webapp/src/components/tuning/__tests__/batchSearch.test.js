/**
 * Finding batches by name as people type.
 * Run with: cd webapp && npm test -- batchSearch
 */
import { is_pattern, pattern_matches, match_name, highlight_parts, closest_name } from '../batchSearch';

describe('batchSearch', () => {
  it('ranks a name that starts with what was typed first, then words, then the starts of words', () => {
    const names = ['regression-night', 'night-indoor', 'midnight', 'night', 'n-i-g-h-t'];
    const ranked = names.map(name => ({ name, match: match_name(name, 'night') })).filter(n => n.match).sort((a, b) => b.match.score - a.match.score).map(n => n.name);
    expect(ranked).toEqual(['night', 'night-indoor', 'regression-night', 'midnight', 'n-i-g-h-t']);
    expect(match_name('night-indoor', 'nin').ranges).toEqual([[0, 1], [6, 8]]);
    expect(match_name('low-light-5lux', 'll5').ranges).toEqual([[0, 1], [4, 5], [10, 11]]);
    // letters scattered inside words are noise
    expect(match_name('night-indoor', 'hdr')).toBeNull();
    expect(match_name('night-indoor', 'xyz')).toBeNull();
    expect(match_name('night-indoor', '  ')).toEqual({ score: 0, ranges: [] });
  });

  it('highlights the word that matched, not an earlier piece of a word', () => {
    expect(match_name('hdr-indoor-in', 'in').ranges).toEqual([[4, 6]]);
    expect(highlight_parts('night-indoor', [[0, 1], [6, 8]])).toEqual([
      { text: 'n', matched: true }, { text: 'ight-', matched: false }, { text: 'in', matched: true }, { text: 'door', matched: false },
    ]);
    expect(highlight_parts('ci')).toEqual([{ text: 'ci', matched: false }]);
  });

  it('knows what a pattern matches', () => {
    expect(is_pattern('night-*')).toBe(true);
    expect(is_pattern('night-1')).toBe(false);
    const names = ['night-1', 'night-22', 'day-1', 'night.1'];
    expect(pattern_matches('night-*', names)).toEqual(['night-1', 'night-22']);
    expect(pattern_matches('night-?', names)).toEqual(['night-1']);
    expect(pattern_matches('*-[12]', names)).toEqual(['night-1', 'day-1']);
    expect(pattern_matches('night[', names)).toEqual([]);
  });

  it('guesses the name behind a typo', () => {
    const names = ['nightly', 'night-1', 'ci', 'hdr'];
    expect(closest_name('nighly', names)).toBe('nightly');
    expect(closest_name('Nightyl', names)).toBe('nightly');
    expect(closest_name('cu', names)).toBe('ci');
    expect(closest_name('release', names)).toBeUndefined();
    expect(closest_name('ci', names)).toBeUndefined();
    expect(closest_name('CI', names)).toBe('ci');
  });
});
