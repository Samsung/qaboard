import { compute_options } from '../dynamicOptions';
import { option_changes, runs_of_changes } from '../optionChanges';

const hashes = files => Object.fromEntries(Object.entries(files).map(([path, md5]) => [path, md5 ? { md5 } : {}]));
const changes_of = (views, name, files, files_ref, selected = {}) => {
  const manifests = { new: hashes(files), reference: files_ref && hashes(files_ref) };
  const { options } = compute_options(views, manifests.new);
  return { option: options[name], changes: option_changes(options[name], name, { views, selected, manifests }) };
};
const stages = [{ name: 'Stages', path: 'stages/:stage.png' }];

describe('the values of an option whose files changed', () => {
  it('compares the hashes of each value', () => {
    const { option, changes } = changes_of(stages, 'stage',
      { 'stages/0.png': 'a', 'stages/1.png': 'b', 'stages/2.png': 'c', 'stages/3.png': 'd', 'stages/4.png': null },
      { 'stages/0.png': 'a', 'stages/1.png': 'b', 'stages/2.png': 'X', 'stages/4.png': null });
    // nothing is said of those the reference doesn't have, or without a hash
    expect(changes).toEqual({ 0: 'same', 1: 'same', 2: 'different' });
    expect(runs_of_changes(option, changes)).toEqual([{ state: 'same', from: 0, to: 0 }, { state: 'same', from: 1, to: 1 }, { state: 'different', from: 2, to: 2 }]);
  });

  it('looks at every visualization that uses the option, with the other options as they are', () => {
    const views = [{ name: 'Image', path: ':crop/:stage.png' }, { name: 'Profile', path: 'profiles/:stage.txt' }];
    const files = { 'a/1.png': '1', 'a/2.png': '2', 'b/1.png': '3', 'b/2.png': '4', 'profiles/1.txt': '5', 'profiles/2.txt': '6' };
    const reference = { ...files, 'b/1.png': 'X', 'profiles/2.txt': 'X' };
    expect(changes_of(views, 'stage', files, reference, { crop: ['a'], stage: ['1'] }).changes).toEqual({ 1: 'same', 2: 'different' });
    expect(changes_of(views, 'stage', files, reference, { crop: ['b'], stage: ['1'] }).changes).toEqual({ 1: 'different', 2: 'different' });
  });

  it('says nothing without a reference', () => {
    expect(changes_of(stages, 'stage', { 'stages/0.png': 'a', 'stages/1.png': 'b' }, undefined).changes).toEqual({});
  });

  it('marks long sequences by parts', () => {
    const frames = change => Object.fromEntries(Array.from({ length: 50 }, (_, i) => [`stages/${String(i).padStart(3, '0')}.png`, change && i >= 40 ? 'X' : 'a']));
    const { option, changes } = changes_of(stages, 'stage', frames(true), frames(false));
    expect(runs_of_changes(option, changes)).toEqual([{ state: 'same', from: 0, to: 39 }, { state: 'different', from: 40, to: 49 }]);
  });
});
